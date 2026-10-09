"""Adaptador EMBARCADO do provedor de polimento (``wisprflow.polish``): um LLM da Hugging
Face no próprio processo, como o Whisper — sem servidor, sem chave, 100% offline.

Só a parte que fala com o modelo; o contrato (texto vazio, limpeza e guardas da resposta,
motivos, telemetria, nunca levantar) é do ``polish``. Aqui ficam:

- o cache de UM modelo ativo (trocar de modelo substitui o anterior, liberando RAM);
- o carregamento pelo mesmo carregador do Whisper (``model.load_pretrained``: cache
  primeiro, download com a rede ligada só durante a busca) no dispositivo escolhido pelo
  usuário (``provider.device``, o mesmo do Whisper; ``None`` = automático). O dispositivo
  vale ao CARREGAR: trocá-lo com o modelo já em memória só vale no próximo carregamento
  (ao reiniciar o app ou trocar de modelo) — como o Whisper, que também pede reinício;
- a pré-carga em segundo plano (``preload``): o ditado nunca espera o carregamento, que
  na 1ª vez inclui baixar o modelo; falha recente não é retentada a cada ditado;
- a geração limitada em duas frentes: teto de tokens ~ tamanho do texto cru e prazo de
  parede via ``StoppingCriteria`` DENTRO do ``generate()`` (não se abandona uma thread
  gerando na GPU).

Roda em precisão cheia (sem GGUF): mais RAM que um servidor GGUF Q4, porém ZERO
dependência nova (``torch``/``transformers`` já são core e já vão no ``.exe``) e nenhum
processo externo. Imports pesados são lazy — importar este módulo segue barato.
"""

from __future__ import annotations

import threading
import time

# Padrões deste adaptador; a janela e a bandeja os leem pelo catálogo (``polish.CATALOG``).
DEFAULT_EMBEDDED_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
DEFAULT_MAX_NEW_TOKENS = 512
DEFAULT_EMBEDDED_TIMEOUT_S = 30.0  # prazo de parede p/ o generate() (espelha o servidor local)

# Modelos pequenos (instruct, bom PT-BR, licença limpa) sugeridos na UI; baixados da
# HF como o Whisper. Ver a pesquisa de modelos locais nas notas do projeto.
SUGGESTED_EMBEDDED_MODELS = [
    "Qwen/Qwen2.5-1.5B-Instruct",
    "Qwen/Qwen2.5-0.5B-Instruct",
    "Polygl0t/Tucano2-qwen-1.5B-Instruct",
    "google/gemma-3-1b-it",
]

_lock = threading.Lock()
_state: dict = {}  # {"id", "tokenizer", "model", "device"} — só UM modelo ativo

# Pré-carga em segundo plano (A4): o ditado nunca espera o carregamento do modelo, que na
# 1ª vez inclui baixar ~3 GB. Falha recente não é retentada a cada ditado.
_RETRY_AFTER_S = 60.0
_preload_guard = threading.Lock()
_preloading: set[str] = set()
_preload_failures: dict[str, float] = {}  # modelo → monotonic() da última falha


def is_loaded(model_id: str) -> bool:
    """True quando ``model_id`` já está em memória."""
    return _state.get("id") == model_id


def prepare(provider) -> None:
    """Carrega o modelo de ``provider`` bloqueando (o bench cronometra); levanta em falha."""
    _load(provider.model, provider.device)


def preload(provider) -> bool:
    """Carrega o modelo de ``provider`` numa thread em segundo plano; ``True`` se começou agora.

    Não faz nada se o modelo já está pronto, já está carregando ou falhou há menos de
    ``_RETRY_AFTER_S`` (sem rede, um download que falha não recomeça a cada ditado).
    """
    model_id, device = provider.model, provider.device
    if is_loaded(model_id):
        return False
    with _preload_guard:
        if model_id in _preloading:
            return False
        failed = _preload_failures.get(model_id)
        if failed is not None and time.monotonic() - failed < _RETRY_AFTER_S:
            return False
        _preloading.add(model_id)

    def _run() -> None:
        try:
            _load(model_id, device)
            _preload_failures.pop(model_id, None)
        except Exception as exc:  # cache miss sem rede, OOM... o ditado segue com o cru
            _preload_failures[model_id] = time.monotonic()
            print(f"[polish-embedded] não carregou {model_id}: {exc}", flush=True)
        finally:
            with _preload_guard:
                _preloading.discard(model_id)

    print(f"[polish-embedded] carregando {model_id} em segundo plano", flush=True)
    threading.Thread(target=_run, daemon=True, name="PolishPreload").start()
    return True


def generate(provider, messages: list[dict], text: str) -> str:
    """Resposta crua do modelo para ``messages``; nunca espera o carregamento.

    Sem o modelo em memória, dispara a pré-carga e levanta ``NotReady``. O ``generate()``
    roda na ÚNICA thread do worker; num device lento (CPU/Arc) ele poderia travar o
    paste. Por isso é limitado em DUAS frentes: um teto de tokens ~ ao tamanho do texto
    cru (polish não expande) e o prazo de parede ``provider.timeout`` — se estourar,
    levanta ``DeadlineExceeded`` em vez de devolver um polish truncado.
    """
    from .polish import DeadlineExceeded, NotReady  # lazy: o polish importa este módulo

    if not is_loaded(provider.model):
        loading = preload(provider) or provider.model in _preloading
        raise NotReady(loading)

    import torch
    from transformers import StoppingCriteria, StoppingCriteriaList

    tokenizer, mdl, device = _load(provider.model, provider.device)  # já em memória
    # return_dict=True → BatchEncoding com input_ids + attention_mask. Robusto entre
    # versões (transformers 5.x não devolve mais um Tensor cru de apply_chat_template).
    # enable_thinking=False desliga o "raciocínio" de modelos Qwen3-like; ignorado pelos sem.
    templ = {"add_generation_prompt": True, "return_tensors": "pt", "return_dict": True}
    try:
        inputs = tokenizer.apply_chat_template(messages, enable_thinking=False, **templ)
    except TypeError:
        inputs = tokenizer.apply_chat_template(messages, **templ)
    inputs = inputs.to(device)

    # Teto de tokens ~ tamanho do texto cru + margem: o polish não expande, então não
    # deixa o modelo divagar 512 tokens num ditado curto (a maior economia de tempo).
    n_text = len(tokenizer(text, add_special_tokens=False).input_ids)
    cap = max(16, min(provider.max_new_tokens, n_text + 64))

    class _Deadline(StoppingCriteria):  # para o generate() ao estourar o tempo de parede
        def __init__(self, seconds: float) -> None:
            self.until = time.monotonic() + seconds
            self.hit = False

        def __call__(self, *_a, **_k) -> bool:
            self.hit = self.hit or time.monotonic() > self.until
            return self.hit

    deadline = _Deadline(provider.timeout)
    with torch.no_grad():
        generated = mdl.generate(
            **inputs,
            max_new_tokens=cap,
            do_sample=False,  # greedy: determinístico, menos alucinação na limpeza
            repetition_penalty=1.1,  # freia loops/verbosidade comuns em modelos pequenos
            pad_token_id=(tokenizer.pad_token_id or tokenizer.eos_token_id),
            stopping_criteria=StoppingCriteriaList([deadline]),
        )
    if deadline.hit:  # lento demais → não devolve um polish truncado
        raise DeadlineExceeded(f"passou de {provider.timeout:.0f} s")
    new_tokens = generated[0][inputs["input_ids"].shape[-1] :]
    return tokenizer.decode(new_tokens, skip_special_tokens=True)


def _load(model_id: str, device: str | None = None):
    """Carrega (e cacheia) tokenizer + modelo do HF em ``device``. Lança em falha.

    O carregamento é o mesmo do Whisper (``wisprflow.model.load_pretrained``: cache
    primeiro, download com a rede ligada só durante a busca; ``device=None`` = o melhor
    disponível). Aqui fica só o cache de UM modelo ativo: trocar de ``model_id`` substitui
    o anterior; o mesmo ``model_id`` segue no device em que já carregou.
    """
    if _state.get("id") == model_id:
        return _state["tokenizer"], _state["model"], _state["device"]
    with _lock:
        if _state.get("id") == model_id:  # checa de novo dentro do lock
            return _state["tokenizer"], _state["model"], _state["device"]

        from .model import load_pretrained  # lazy: torch/transformers só ao carregar

        loaded = load_pretrained(model_id, "causal-lm", device=device)
        _state.clear()  # libera o modelo anterior ao trocar
        _state.update(
            id=model_id, tokenizer=loaded.preprocessor, model=loaded.model, device=loaded.device
        )
        return loaded.preprocessor, loaded.model, loaded.device
