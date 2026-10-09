"""Gerador de frases adaptativas: modelo, validação e falhas — sem rede.

O cliente OpenAI-compatível é sempre um falso injetado; as exceções são as do SDK
``openai`` (extra ``training``) para simular 404/400/timeout como o OpenRouter devolve.
"""

from pathlib import Path
from types import SimpleNamespace

import openai
import pytest

from wisprflow.training import adaptive_generator as ag

# As exceções do SDK recebem Request/Response do cliente HTTP dele: ``httpx2`` no openai 3,
# ``httpx`` no 2.x. O pyproject não fixa a versão, então o teste acompanha a instalada.
try:
    import httpx2 as httpx
except ImportError:
    import httpx

WORDS = ["exceção", "paralelepípedo"]
GOOD = [
    "A exceção confirmou a regra durante a reunião de ontem à tarde.",
    "O paralelepípedo solto na calçada quase derrubou o carteiro distraído.",
    "Cada exceção no sistema precisa ser registrada com cuidado e atenção.",
]
_URL = "https://openrouter.ai/api/v1/chat/completions"


class _FakeClient:
    """Imita ``client.chat.completions.create``: devolve ``content`` ou levanta ``exc``."""

    def __init__(self, content=None, *, exc=None, choices=True):
        self.calls = []
        self._content, self._exc, self._choices = content, exc, choices
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self._exc is not None:
            raise self._exc
        message = SimpleNamespace(content=self._content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)] if self._choices else [])


def _status_error(cls, status, message):
    response = httpx.Response(
        status, request=httpx.Request("POST", _URL), json={"error": {"message": message}}
    )
    return cls(message, response=response, body={"error": {"message": message}})


@pytest.fixture
def queue(data_dir, monkeypatch):
    """Fila em tmp_path com uma frase prévia; sem o OPENROUTER_MODEL do .env do dev."""
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)  # load_dotenv() roda no import
    ag._save_queue(["frase antiga"])
    return data_dir / "sentences_queue.json"


def test_queue_roundtrip(data_dir):
    assert ag.queue_size() == 0

    ag._save_queue(["a", "b", "c"])
    assert ag.queue_size() == 3

    batch = ag.pop_sentences(2)
    assert batch == ["a", "b"]
    assert ag.queue_size() == 1

    assert ag.pop_sentences(10) == ["c"]
    assert ag.queue_size() == 0


# --- modelo ---------------------------------------------------------------------------


def test_padrao_sem_openrouter_model(monkeypatch):
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    assert ag.resolve_model() == "google/gemini-3.5-flash-lite" == ag.DEFAULT_MODEL


def test_openrouter_model_explicito_e_respeitado(monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", " vendor/modelo ")
    assert ag.resolve_model() == "vendor/modelo"
    monkeypatch.setenv("OPENROUTER_MODEL", "  ")
    assert ag.resolve_model() == ag.DEFAULT_MODEL


def test_modelo_aposentado_explicito_e_usado_com_aviso(queue, monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_MODEL", "google/gemini-2.0-flash-001")
    client = _FakeClient("\n".join(GOOD))

    ag.generate_sentences(WORDS, n=3, client=client)

    assert client.calls[0]["model"] == "google/gemini-2.0-flash-001"  # escolha do usuário
    out = capsys.readouterr().out
    assert "Aviso: OPENROUTER_MODEL=google/gemini-2.0-flash-001" in out
    assert f"OPENROUTER_MODEL={ag.DEFAULT_MODEL}" in out
    assert ag.retired_model_warning(ag.DEFAULT_MODEL) is None


def test_env_example_nao_fixa_modelo():
    text = (Path(__file__).resolve().parents[1] / ".env.example").read_text(encoding="utf-8")
    pinned = [ln for ln in text.splitlines() if ln.strip().startswith("OPENROUTER_MODEL=")]
    assert pinned == []  # instalação nova segue o padrão do código
    assert ag.DEFAULT_MODEL in text


def test_modelo_e_prompt_enviados():
    client = _FakeClient("\n".join(GOOD))

    ag.request_sentences(WORDS, n=3, model="vendor/x", client=client)

    call = client.calls[0]
    assert call["model"] == "vendor/x"
    user = call["messages"][-1]["content"]
    assert "exatamente 3 frases" in user
    assert "exceção, paralelepípedo" in user
    assert "Termine cada frase com ponto final" in user


# --- validação ------------------------------------------------------------------------


def test_validacao_limpa_marcadores_e_descarta_invalidas():
    raw = "\n".join(
        [
            "Aqui estão as frases pedidas:",
            f"1. {GOOD[0]}",
            f"- {GOOD[1]}",
            f"“{GOOD[2]}”",
            "Uma frase qualquer sem nenhuma das palavras que foram pedidas.",
            "Exceção rara.",
            "A exceção #1 do sistema falhou ontem à noite no servidor principal.",
            GOOD[0],
        ]
    )

    valid, rejected = ag.validate_sentences(raw, WORDS, n=10)

    assert valid == GOOD
    assert [reason for _, reason in rejected] == [
        "sem palavra-alvo",
        "sem palavra-alvo",
        "2 palavras",
        "símbolo fora da pontuação básica",
        "repetida",
    ]


def test_frase_sem_pontuacao_final_ganha_ponto():
    # A leitura guiada calcula o WER com pontuação e o Whisper pontua o fim da fala:
    # sem o ponto, cada frase da fila custaria um erro falso.
    raw = (
        "O paralelepípedo solto na calçada quase derrubou o carteiro\n"
        "Você já enviou a exceção para o time de suporte hoje?\n"
        "Ele repetiu que a exceção era “inaceitável para todos os clientes”"
    )
    valid, _ = ag.validate_sentences(raw, WORDS, n=3)
    assert valid == [
        "O paralelepípedo solto na calçada quase derrubou o carteiro.",
        "Você já enviou a exceção para o time de suporte hoje?",
        "Ele repetiu que a exceção era “inaceitável para todos os clientes”.",
    ]


def test_validacao_respeita_a_quantidade_pedida():
    valid, rejected = ag.validate_sentences("\n".join(GOOD), WORDS, n=2)
    assert valid == GOOD[:2]
    assert rejected == [(GOOD[2], "além da quantidade pedida")]


def test_palavras_alvo_com_pontuacao_do_analisador():
    # error_analyzer entrega tokens de .lower().split(): "exceção," / "paralelepípedo."
    valid, _ = ag.validate_sentences("\n".join(GOOD), ["exceção,", "Paralelepípedo."], n=3)
    assert valid == GOOD


def test_resposta_valida_entra_na_fila(queue):
    client = _FakeClient("Seguem:\n" + "\n".join(GOOD))

    assert ag.generate_sentences(WORDS, n=3, client=client) == GOOD
    assert ag._load_queue() == ["frase antiga", *GOOD]


# --- falhas: nada entra na fila --------------------------------------------------------


@pytest.mark.parametrize(
    "exc",
    [
        _status_error(openai.NotFoundError, 404, "No endpoints found for vendor/velho."),
        _status_error(openai.BadRequestError, 400, "vendor/velho is not a valid model ID"),
    ],
)
def test_modelo_indisponivel(queue, exc):
    with pytest.raises(ag.GenerationError, match="modelo vendor/velho indisponível"):
        ag.generate_sentences(WORDS, model="vendor/velho", client=_FakeClient(exc=exc))
    assert ag._load_queue() == ["frase antiga"]


def test_timeout(queue):
    exc = openai.APITimeoutError(request=httpx.Request("POST", _URL))
    with pytest.raises(ag.GenerationError, match="tempo esgotado"):
        ag.generate_sentences(WORDS, client=_FakeClient(exc=exc))
    assert ag._load_queue() == ["frase antiga"]


@pytest.mark.parametrize(
    "client", [_FakeClient(None), _FakeClient("  \n"), _FakeClient("x", choices=False)]
)
def test_resposta_sem_conteudo(queue, client):
    with pytest.raises(ag.GenerationError, match="sem conteúdo"):
        ag.generate_sentences(WORDS, client=client)
    assert ag._load_queue() == ["frase antiga"]


def test_resposta_sem_nenhuma_frase_valida(queue):
    client = _FakeClient("Claro! Aqui estão:\n**Frase 1**: exceção!")
    with pytest.raises(ag.GenerationError, match="nenhuma frase válida"):
        ag.generate_sentences(WORDS, client=client)
    assert ag._load_queue() == ["frase antiga"]


def test_sem_chave_levanta_value_error_antes_da_rede(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        ag.request_sentences(WORDS)


def test_falha_de_geracao_nao_e_confundida_com_falta_de_chave():
    # app._run_generation e read_aloud tratam ValueError como "configure a chave".
    assert not issubclass(ag.GenerationError, ValueError)
