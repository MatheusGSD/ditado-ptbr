"""Adaptador EMBARCADO do provedor de polimento (``wisprflow.polish_local``) — sem baixar
modelo nem importar torch.

Pela interface do módulo (``polish.polish_with`` / ``prepare`` / ``preferences_loaded``):
o ditado nunca espera o carregamento (pré-carga em segundo plano, falha recente não
retentada), o caminho de sucesso (template de chat → ``generate()`` com teto de tokens e
prazo de parede → decodificação → limpeza/guardas do contrato) e o dispositivo escolhido
pelo usuário. A fronteira falsa é o carregador (``model.load_pretrained``) e os módulos
``torch``/``transformers`` — a geração real é validada ao vivo, como o Whisper.
"""

import sys
import threading
import time
import types
from contextlib import nullcontext

import pytest

from wisprflow import model, polish, polish_local, settings


@pytest.fixture(autouse=True)
def estado_limpo(monkeypatch):
    """Isola o estado do adaptador (modelo ativo, pré-cargas e falhas) entre testes."""
    monkeypatch.setattr(polish_local, "_state", {})
    monkeypatch.setattr(polish_local, "_preloading", set())
    monkeypatch.setattr(polish_local, "_preload_failures", {})


def _espera(cond, segundos=5.0):
    fim = time.monotonic() + segundos
    while not cond() and time.monotonic() < fim:
        time.sleep(0.01)
    return cond()


def _embarcado(**kw):
    return polish.provider_for("embedded", model="Org/M", **kw)


# --- falsos: tokenizer, modelo, carregador e as libs ---------------------------------------


class _Ids(list):
    @property
    def shape(self):
        return (1, len(self))


class _Batch(dict):
    def to(self, device):
        self.device = device
        return self


class FakeTokenizer:
    """3 tokens de prompt; a fala vira um token por palavra; decodifica o que foi gerado."""

    pad_token_id = None
    eos_token_id = 0

    def __init__(self, reply="Texto limpo.", thinking=True):
        self.reply, self.thinking = reply, thinking
        self.templates = []

    def apply_chat_template(self, messages, **kw):
        if "enable_thinking" in kw and not self.thinking:
            raise TypeError("enable_thinking inesperado")
        self.templates.append((messages, kw))
        return _Batch(input_ids=_Ids([1, 2, 3]))

    def __call__(self, text, add_special_tokens=True):
        return types.SimpleNamespace(input_ids=text.split())

    def decode(self, tokens, skip_special_tokens=False):
        assert list(tokens) == ["NOVO"] and skip_special_tokens  # só o que foi gerado
        return self.reply


class FakeLM:
    """``generate()`` que consulta o critério de parada (o prazo) depois de ``delay`` s."""

    def __init__(self, delay=0.0):
        self.delay, self.kwargs = delay, None

    def generate(self, **kw):
        self.kwargs = kw
        time.sleep(self.delay)
        for criterion in kw["stopping_criteria"]:
            criterion(None, None)
        return [[1, 2, 3, "NOVO"]]


@pytest.fixture
def libs(monkeypatch):
    """``torch``/``transformers`` falsos: só o que o adaptador usa."""
    torch = types.ModuleType("torch")
    torch.no_grad = nullcontext
    tf = types.ModuleType("transformers")
    tf.StoppingCriteria = type("StoppingCriteria", (), {})
    tf.StoppingCriteriaList = list
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", tf)


@pytest.fixture
def loader(monkeypatch):
    """``model.load_pretrained`` falso; ``loader.calls`` = (modelo, tipo, device)."""
    state = types.SimpleNamespace(calls=[], tokenizer=FakeTokenizer(), lm=FakeLM(), error=None)

    def load_pretrained(model_id, kind, *, device=None, **kw):
        state.calls.append((model_id, kind, device))
        if state.error is not None:
            raise state.error
        return types.SimpleNamespace(
            preprocessor=state.tokenizer, model=state.lm, device=device or "cpu"
        )

    monkeypatch.setattr(model, "load_pretrained", load_pretrained)
    return state


# --- o ditado nunca espera o carregamento ----------------------------------------------------


def test_sem_modelo_em_memoria_segue_com_o_cru(monkeypatch):
    solta, chamadas = threading.Event(), []

    def load_lento(model_id, kind, *, device=None, **kw):
        chamadas.append(model_id)
        solta.wait(5)
        return types.SimpleNamespace(preprocessor=None, model=None, device="cpu")

    monkeypatch.setattr(model, "load_pretrained", load_lento)
    t0 = time.monotonic()
    result = polish.polish_with(_embarcado(), "oi cru")
    assert (result.text, result.reason) == ("oi cru", "carregando modelo")
    assert time.monotonic() - t0 < 1  # não esperou o modelo
    # ditado seguinte, ainda carregando: mesma resposta e nenhuma carga nova
    assert polish.polish_with(_embarcado(), "de novo").reason == "carregando modelo"
    solta.set()
    assert _espera(lambda: polish_local.is_loaded("Org/M"))
    assert chamadas == ["Org/M"]


def test_falha_recente_nao_recomeca_a_cada_ditado(loader, monkeypatch):
    loader.error = OSError("sem rede para baixar o modelo")
    assert polish_local.preload(_embarcado()) is True
    assert _espera(lambda: "Org/M" not in polish_local._preloading)
    result = polish.polish_with(_embarcado(), "oi cru")
    assert (result.text, result.reason) == ("oi cru", "modelo indisponível")
    assert len(loader.calls) == 1  # dentro do intervalo: não tentou baixar de novo

    monkeypatch.setattr(polish_local, "_RETRY_AFTER_S", 0.0)  # passado o intervalo, tenta
    assert polish_local.preload(_embarcado()) is True
    assert _espera(lambda: len(loader.calls) == 2)


def test_modelo_pronto_nao_pre_carrega(loader):
    polish.prepare(_embarcado())
    assert polish_local.preload(_embarcado()) is False
    assert len(loader.calls) == 1


def test_trocar_de_modelo_substitui_o_anterior(loader):
    polish.prepare(_embarcado())
    polish.prepare(polish.provider_for("embedded", model="Org/Outro"))
    assert polish_local.is_loaded("Org/Outro") and not polish_local.is_loaded("Org/M")


# --- dispositivo: a escolha do usuário, como o Whisper ---------------------------------------


@pytest.mark.parametrize(("escolha", "device"), [("cpu", "cpu"), ("auto", None)])
def test_carrega_no_dispositivo_escolhido(loader, data_dir, escolha, device):
    settings.save_settings(
        {"polish_enabled": True, "polish_provider": "embedded", "device": escolha}
    )
    polish.preferences_loaded()  # o app (re)leu as Configurações: o modelo sobe
    assert _espera(lambda: loader.calls)
    assert loader.calls == [(polish_local.DEFAULT_EMBEDDED_MODEL, "causal-lm", device)]


# --- caminho de sucesso ------------------------------------------------------------------------


def test_gera_decodifica_e_passa_pelo_contrato(loader, libs):
    loader.tokenizer.reply = '<think>hmm</think>"Texto limpo."'
    provider = _embarcado(device="cpu")
    polish.prepare(provider)  # carga bloqueante (o bench cronometra)
    text, info, latency = polish.polish_with(provider, "  ãã texto cru né  ", ["Git"])

    assert text == "Texto limpo."  # limpeza do contrato sobre a decodificação
    assert info == {
        "mode": "polimento",
        "provider": "embedded",
        "model": "Org/M",
        "outcome": "changed",
    }
    assert latency["polish_provider"] == "embedded"
    messages, templ = loader.tokenizer.templates[0]
    assert messages[0]["role"] == "system" and "Git" in messages[0]["content"]
    assert messages[-1] == {"role": "user", "content": "ãã texto cru né"}
    assert templ["enable_thinking"] is False and templ["add_generation_prompt"] is True
    assert loader.calls == [("Org/M", "causal-lm", "cpu")]
    kw = loader.lm.kwargs
    assert kw["input_ids"] == [1, 2, 3]  # o prompt do template
    assert kw["max_new_tokens"] == 4 + 64  # 4 tokens de fala + margem
    assert kw["do_sample"] is False
    assert kw["pad_token_id"] == 0  # sem pad: usa o eos


def test_teto_de_tokens_acompanha_o_texto_cru(loader, libs):
    provider = _embarcado(max_new_tokens=100)
    polish.prepare(provider)
    polish.polish_with(provider, "palavra " * 20)  # 20 tokens + 64 de margem = 84
    assert loader.lm.kwargs["max_new_tokens"] == 84
    polish.polish_with(provider, "palavra " * 60)  # 124 > teto pedido
    assert loader.lm.kwargs["max_new_tokens"] == 100


def test_template_sem_enable_thinking(loader, libs):
    loader.tokenizer.thinking = False  # tokenizer antigo: não aceita o parâmetro
    polish.prepare(_embarcado())
    assert polish.polish_with(_embarcado(), "oi cru").text == "Texto limpo."
    assert "enable_thinking" not in loader.tokenizer.templates[0][1]


def test_prazo_de_parede_devolve_o_cru(loader, libs):
    loader.lm.delay = 0.1
    provider = _embarcado(timeout=0.01)
    polish.prepare(provider)
    result = polish.polish_with(provider, "oi cru")
    assert (result.text, result.reason) == ("oi cru", "prazo total")  # mesmo motivo do HTTP


def test_erro_na_geracao_devolve_o_cru(loader, libs):
    def quebra(**kw):
        raise RuntimeError("XPU out of memory")

    loader.lm.generate = quebra
    polish.prepare(_embarcado())
    result = polish.polish_with(_embarcado(), "oi cru")
    assert (result.text, result.reason) == ("oi cru", "erro: RuntimeError")
